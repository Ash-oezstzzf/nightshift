"""Model clients: the Ollama chat client, a scripted fake for tests and evals, and a readiness probe.

Why the shape: the loop needs one call that returns content, thinking, tool calls and token counts in
a single normalised form (`contracts.ChatResult`), whatever the model server's reply looked like. The
model server is untrusted (TB2): replies are size-capped, parsed defensively, and every failure becomes
a `ModelError` with a fixed, safe message, never exception text, so nothing internal can reach a
client or a log through it (C-16, C-22). Outbound calls go only to `Settings.ollama_url` (no SSRF),
ignore proxy environment variables, never follow redirects, and always have connect and read timeouts.
"""

from __future__ import annotations

import copy
import inspect
import json
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from nightshift.agent.model_json import load_model_json
from nightshift.config import Settings
from nightshift.contracts import ChatResult

MAX_RESPONSE_BYTES = 4 * 1024 * 1024  # a reply larger than this is refused (bounded memory)
KEEP_ALIVE = "10m"
TAGS_TIMEOUT_S = 10.0

ModelErrorKind = Literal["timeout", "unreachable", "missing", "http", "bad_response", "exhausted"]

_SAFE_MESSAGES: dict[str, str] = {
    "timeout": "The model did not answer in time.",
    "unreachable": "The model server is unreachable.",
    "missing": "The model is not installed on the model server.",
    "http": "The model server returned an error.",
    "bad_response": "The model server sent an answer that could not be read.",
    "exhausted": "The scripted model has no more answers.",
}


class ModelError(Exception):
    """A model call failed. `str(error)` is a fixed message that is safe to show to a person."""

    def __init__(self, kind: ModelErrorKind, status_code: int | None = None) -> None:
        self.kind: ModelErrorKind = kind
        self.status_code = status_code
        message = _SAFE_MESSAGES[kind]
        if kind == "http" and status_code is not None:
            message = f"The model server answered with HTTP {status_code}."
        self.message = message
        super().__init__(message)


# --------------------------------------------------------------------------------------------------
# Reply parsing (shared by OllamaChat and tests)
# --------------------------------------------------------------------------------------------------


def _split_think(content: str, thinking: str) -> tuple[str, str]:
    """The always-thinking qwen3 build may put its reasoning in `content` as <think>...</think>.
    Move it to `thinking` so the loop parses only the answer."""
    if "</think>" not in content:
        return content, thinking
    head, _, tail = content.partition("</think>")
    head = head.replace("<think>", "").strip()
    merged = "\n".join(part for part in (thinking.strip(), head) if part)
    return tail.strip(), merged


def normalise_tool_calls(raw: object) -> list[dict[str, Any]]:
    """Ollama's `message.tool_calls` as `[{"name": str, "arguments": dict | str}]`.

    Arguments that arrive as a JSON string are decoded; anything that is not an object is passed on
    unchanged, so the loop can reject it as an invalid step instead of silently dropping the call."""
    calls: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return calls
    for item in raw:
        if not isinstance(item, dict):
            continue
        fn = item.get("function", item)
        if not isinstance(fn, dict):
            continue
        name = fn.get("name")
        if not isinstance(name, str) or not name:
            continue
        args: object = fn.get("arguments", {})
        if isinstance(args, str):
            try:
                decoded = load_model_json(args) if args.strip() else {}
            except ValueError:
                decoded = args
            args = decoded
        if args is None:
            args = {}
        calls.append({"name": name[:100], "arguments": args})
    return calls


def _int_field(body: dict[str, Any], key: str) -> int:
    value = body.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def parse_chat_response(body: object, duration_ms: float) -> ChatResult:
    """Turn an Ollama /api/chat reply into a ChatResult, or raise ModelError(bad_response)."""
    if not isinstance(body, dict):
        raise ModelError("bad_response")
    message = body.get("message")
    if not isinstance(message, dict):
        raise ModelError("bad_response")
    content = message.get("content") or ""
    thinking = message.get("thinking") or ""
    if not isinstance(content, str) or not isinstance(thinking, str):
        raise ModelError("bad_response")
    content, thinking = _split_think(content, thinking)
    return ChatResult(
        content=content,
        thinking=thinking,
        tool_calls=normalise_tool_calls(message.get("tool_calls")),
        prompt_tokens=_int_field(body, "prompt_eval_count"),
        completion_tokens=_int_field(body, "eval_count"),
        duration_ms=round(duration_ms, 1),
    )


# --------------------------------------------------------------------------------------------------
# Ollama
# --------------------------------------------------------------------------------------------------


async def _read_capped(response: httpx.Response) -> bytes:
    """Read a streamed body, refusing anything over MAX_RESPONSE_BYTES."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > MAX_RESPONSE_BYTES:
            raise ModelError("bad_response")
        chunks.append(chunk)
    return b"".join(chunks)


def _http_error(status: int) -> ModelError:
    return ModelError("missing", status) if status == 404 else ModelError("http", status)


class OllamaChat:
    """`contracts.ChatModel` over Ollama's /api/chat (non-streaming).

    `num_predict` is an extra keyword the loop passes to cap each call's output (C-22); the shared
    `ChatModel` protocol does not have it, so the loop checks for it before passing it."""

    def __init__(self, settings: Settings | None = None, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings or Settings()
        self.name = self.settings.model
        self._url = f"{self.settings.ollama_url.rstrip('/')}/api/chat"
        self._timeout = httpx.Timeout(self.settings.request_timeout_s, connect=self.settings.connect_timeout_s)
        self._transport = transport

    def build_request(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        format: dict[str, Any] | None = None,
        think: bool = False,
        num_predict: int | None = None,
    ) -> dict[str, Any]:
        """The JSON body for one call (separate so tests can check its exact shape)."""
        s = self.settings
        options: dict[str, Any] = {"temperature": s.temperature, "seed": s.seed, "num_ctx": s.num_ctx}
        if s.num_gpu >= 0:
            options["num_gpu"] = s.num_gpu
        if num_predict is not None:
            options["num_predict"] = num_predict
        body: dict[str, Any] = {
            "model": s.model,
            "messages": messages,
            "stream": False,
            "think": think,
            "keep_alive": KEEP_ALIVE,
            "options": options,
        }
        if tools:
            body["tools"] = tools
        if format is not None:
            body["format"] = format
        return body

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        format: dict[str, Any] | None = None,
        think: bool = False,
        num_predict: int | None = None,
    ) -> ChatResult:
        body = self.build_request(messages, tools=tools, format=format, think=think, num_predict=num_predict)
        started = time.monotonic()
        try:
            async with (
                httpx.AsyncClient(
                    timeout=self._timeout, transport=self._transport, trust_env=False, follow_redirects=False
                ) as client,
                client.stream("POST", self._url, json=body) as response,
            ):
                if response.status_code != 200:
                    raise _http_error(response.status_code)
                raw = await _read_capped(response)
        except httpx.TimeoutException:
            raise ModelError("timeout") from None
        except httpx.TransportError:
            raise ModelError("unreachable") from None
        except httpx.HTTPError:
            raise ModelError("http") from None
        try:
            decoded = load_model_json(raw)
        except ValueError:
            raise ModelError("bad_response") from None
        return parse_chat_response(decoded, (time.monotonic() - started) * 1000)


# --------------------------------------------------------------------------------------------------
# Readiness and startup check (C-22, T-49)
# --------------------------------------------------------------------------------------------------


class ModelStatus(BaseModel):
    """Whether the configured model is installed. `digest` is for the startup log and eval reports
    (T-49), never for public responses."""

    model: str
    available: bool
    status: Literal["ok", "unreachable", "missing"]
    digest: str | None = None


def _names(model: str) -> set[str]:
    return {model, f"{model}:latest"} if ":" not in model else {model}


async def check_model(settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> ModelStatus:
    """GET /api/tags and look for the configured model. Never raises: any failure to reach or read
    the server is `unreachable`; a readable list without the model is `missing`."""
    url = f"{settings.ollama_url.rstrip('/')}/api/tags"
    timeout = httpx.Timeout(min(TAGS_TIMEOUT_S, settings.request_timeout_s), connect=settings.connect_timeout_s)
    unreachable = ModelStatus(model=settings.model, available=False, status="unreachable")
    try:
        async with (
            httpx.AsyncClient(timeout=timeout, transport=transport, trust_env=False, follow_redirects=False) as client,
            client.stream("GET", url) as response,
        ):
            if response.status_code != 200:
                return unreachable
            raw = await _read_capped(response)
        body = json.loads(raw)
    except (httpx.HTTPError, ModelError, ValueError):
        return unreachable
    models = body.get("models") if isinstance(body, dict) else None
    if not isinstance(models, list):
        return unreachable
    wanted = _names(settings.model)
    for item in models:
        if not isinstance(item, dict):
            continue
        names = {item.get("name"), item.get("model")}
        if wanted & {n for n in names if isinstance(n, str)}:
            digest = item.get("digest")
            return ModelStatus(
                model=settings.model,
                available=True,
                status="ok",
                digest=digest[:128] if isinstance(digest, str) else None,
            )
    return ModelStatus(model=settings.model, available=False, status="missing")


# --------------------------------------------------------------------------------------------------
# Fake model
# --------------------------------------------------------------------------------------------------

ChatScript = Callable[
    [list[dict[str, Any]], list[dict[str, Any]] | None, dict[str, Any] | None, bool],
    ChatResult | Awaitable[ChatResult],
]
ScriptItem = ChatResult | str | dict[str, Any] | BaseException


@dataclass
class FakeRequest:
    """One recorded call to FakeChat (messages are deep-copied at call time)."""

    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]] | None
    format: dict[str, Any] | None
    think: bool
    num_predict: int | None = None


@dataclass
class FakeChat:
    """A scripted `ChatModel` for tests and evals without a model.

    `responses` is either a sequence (each item a ChatResult; a str, used as `content`; a dict, sent
    as JSON `content`; or an exception to raise) or a function `(messages, tools, format, think)`
    returning a ChatResult (or an awaitable of one). Running out of scripted answers raises
    `ModelError("exhausted")`. Every request is recorded in `requests`."""

    responses: Sequence[ScriptItem] | ChatScript
    name: str = "fake"
    requests: list[FakeRequest] = field(default_factory=list)
    _index: int = field(default=0, init=False, repr=False)

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        format: dict[str, Any] | None = None,
        think: bool = False,
        num_predict: int | None = None,
    ) -> ChatResult:
        self.requests.append(
            FakeRequest(copy.deepcopy(messages), copy.deepcopy(tools), copy.deepcopy(format), think, num_predict)
        )
        if callable(self.responses):
            out = self.responses(messages, tools, format, think)
            if inspect.isawaitable(out):
                out = await out
            return out
        if self._index >= len(self.responses):
            raise ModelError("exhausted")
        item = self.responses[self._index]
        self._index += 1
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, str):
            return ChatResult(content=item)
        if isinstance(item, dict):
            return ChatResult(content=json.dumps(item))
        return item


__all__ = [
    "ChatScript",
    "FakeChat",
    "FakeRequest",
    "ModelError",
    "ModelStatus",
    "OllamaChat",
    "check_model",
    "normalise_tool_calls",
    "parse_chat_response",
]
