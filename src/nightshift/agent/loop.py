"""The investigation loop (SPEC section 9; C-11, C-22, C-25, C-26, C-27).

Why it is built this way:
- The model reaches the shop only through a `ToolClient` limited to the nine read-only tools; this
  module never imports the simulator, the registry or the executor (C-11, T-32, T-41).
- Every step is validated in code before anything runs: the tool must be one that was listed, the
  arguments must match its JSON schema, and an exact repeat is refused (T-42, T-45).
- Tool output is untrusted (TB3): it goes back inside `<tool_result ... trust="untrusted">` with `<`
  and `>` escaped, so text in a log line cannot close the wrapper, and is cut at 3000 characters (C-25).
  It is scanned for instruction-like text and flagged, not removed (C-26).
- Four budgets bound each run: executed tool calls, model calls, tokens and wall time; each model
  call's output is capped with `num_predict` (C-22, LLM10).
- The answer is schema-forced and checked in code; one corrective retry, then `invalid` and no fix
  (C-27). Each run starts from a fresh conversation: no memory between investigations (T-50).
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from jsonschema import SchemaError  # type: ignore[import-untyped]  # no stubs installed
from jsonschema.validators import validator_for  # type: ignore[import-untyped]

from nightshift.agent.checker import CheckResult, check_diagnosis
from nightshift.agent.constrain import (
    ANALYSIS_KEY,
    diagnosis_schema,
    next_step_schema,
    possible_categories,
    versions_in_changes,
)
from nightshift.agent.injection import POSSIBLE_INJECTION, scan_value
from nightshift.agent.llm import ModelError
from nightshift.agent.model_json import load_model_json
from nightshift.agent.prompts import (
    diagnosis_request,
    escape_angle,
    progress_note,
    retry_request,
    system_prompt,
    user_message,
)
from nightshift.config import Settings
from nightshift.contracts import (
    FINAL_ANSWER_TOOL,
    READ_ONLY_TOOLS,
    AlertContext,
    ChatModel,
    ChatResult,
    Diagnosis,
    InvestigationResult,
    StepRecord,
    ToolCallOutcome,
    ToolClient,
    ToolSpec,
    ValidationReport,
    collect_evidence_ids,
    evidence_kind,
)

log = logging.getLogger(__name__)

RESULT_CAP = 3000
PREVIEW_CAP = 600
REASON_CAP = 240
MAX_ARG_ERRORS = 3
FIRST_LOOK = ("get_alerts", "list_changes")
FIRST_LOOK_REASON = "Standard first look."
_TOOL_TIMEOUT_MARGIN_S = 2.0

StopReason = Literal["answer", "tool_budget", "step_budget", "token_budget", "time_budget", "error"]
EventCallback = Callable[[str, dict[str, Any]], Awaitable[None] | None]

Validator = Any  # a jsonschema validator instance (the package ships no type stubs)

# Order in which valid IDs are offered in the corrective retry: the strongest evidence first.
_KIND_ORDER = ("alert", "deploy", "rollback", "flag", "config", "restart", "scale", "metric", "log", "trace")


class _Stop(Exception):
    """Internal: a budget ran out (or the model failed) and the loop must stop."""

    def __init__(self, reason: StopReason, message: str | None = None) -> None:
        super().__init__(reason)
        self.reason: StopReason = reason
        self.message = message


@dataclass
class _Run:
    """State of one investigation. A new one per `investigate` call (no memory across runs)."""

    started: float
    deadline: float
    messages: list[dict[str, Any]]
    steps: list[StepRecord] = field(default_factory=list)
    returned: dict[str, None] = field(default_factory=dict)  # ordered set of evidence IDs
    executed: dict[str, None] = field(default_factory=dict)  # ordered, so prompts are repeatable
    versions: dict[str, list[str]] = field(default_factory=dict)  # per service, seen in list_changes results
    changes_read: bool = False  # list_changes answered at least once
    repeated: set[str] = field(default_factory=set)  # tools whose calls were repeated since the last new result
    first_answer: dict[str, Any] | None = None  # before any correction
    note: str | None = None  # sent after the history with the next step only, so it never piles up
    last_prompt_tokens: int = 0
    tool_calls: int = 0
    loop_calls: int = 0
    model_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class _Choice:
    tool: str | None
    arguments: object
    reason: str
    malformed: str | None = None  # an error message when the reply could not be read as a step


@dataclass(frozen=True)
class _Planned:
    """A tool call that passed every check and may run."""

    result: ChatResult  # the model reply behind it, for the step record
    tool: str
    arguments: dict[str, Any]
    reason: str


@dataclass
class _Answer:
    report: ValidationReport | None = None  # None: the model gave no answer at all
    diagnosis: Diagnosis | None = None
    failed: _Stop | None = None  # why there is no (second) answer


def _call_key(tool: str, args: dict[str, Any]) -> str:
    return f"{tool}|{json.dumps(args, sort_keys=True)}"


def metric_reading(item: dict[str, Any]) -> str:
    """A metric in words: small models overlook that `change_tick` is null and call a healthy service sick."""
    tick, baseline, current = item.get("change_tick"), item.get("baseline"), item.get("current")
    if tick is None:
        return "normal"
    ratio = ""
    if isinstance(baseline, int | float) and isinstance(current, int | float) and baseline > 0:
        ratio = f", now {current / baseline:.1f}x its baseline"
    return f"abnormal since tick {tick}{ratio}"


def model_view(tool: str, payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """What the model sees of a result. Metric points are left out: baseline, current, min, max and
    change_tick say the same in a tenth of the tokens. The step record keeps the full result."""
    items = payload.get("items") if payload is not None else None
    if tool != "query_metrics" or payload is None or not isinstance(items, list):
        return payload
    slim = [
        {**{k: v for k, v in i.items() if k != "points"}, "reading": metric_reading(i)} if isinstance(i, dict) else i
        for i in items
    ]
    return {**payload, "items": slim}


def wrap_result(tool: str, payload: dict[str, Any] | None, error: str | None = None) -> str:
    """`<tool_result tool="name" trust="untrusted">{json}</tool_result>`, escaped and capped."""
    body = json.dumps({"error": error} if error is not None else payload, ensure_ascii=False, separators=(",", ":"))
    body = escape_angle(body)
    note = ""
    if len(body) > RESULT_CAP:
        note = f" [cut at {RESULT_CAP} of {len(body)} characters; narrow the query to see more]"
        body = body[:RESULT_CAP]
    status = ' ok="false"' if error is not None else ""
    return f'<tool_result tool="{tool}" trust="untrusted"{status}>{body}{note}</tool_result>'


def shown_ids(payload: dict[str, Any] | None, content: str) -> list[str]:
    """The evidence IDs of a result that are whole in the text the model was given. A long result is cut,
    and nothing the model never saw may be cited."""
    return sorted(i for i in collect_evidence_ids(payload) if json.dumps(i) in content) if payload else []


def ollama_tools(specs: list[ToolSpec]) -> list[dict[str, Any]]:
    """The tool list in Ollama's function format, so the model sees the signatures."""
    return [
        {"type": "function", "function": {"name": s.name, "description": s.description, "parameters": s.input_schema}}
        for s in specs
    ]


def _parse_object(text: str) -> dict[str, Any] | None:
    s = text.strip()
    if s.startswith("```") and s.endswith("```") and len(s) >= 6:
        s = s[3:-3].removeprefix("json").strip()
    try:
        value = load_model_json(s)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _without_analysis(text: str) -> str:
    """The answer without the free-text analysis, which is not part of `DIAGNOSIS_SCHEMA`."""
    obj = _parse_object(text)
    if obj is None or ANALYSIS_KEY not in obj:
        return text
    return json.dumps({k: v for k, v in obj.items() if k != ANALYSIS_KEY}, ensure_ascii=False)


def _tool_request(tool: str, args: dict[str, Any], reason: str) -> dict[str, Any]:
    """The model's tool call in Ollama's message format."""
    return {"role": "assistant", "content": reason, "tool_calls": [{"function": {"name": tool, "arguments": args}}]}


def _ordered_ids(ids: list[str]) -> list[str]:
    def rank(eid: str) -> int:
        kind = evidence_kind(eid) or ""
        return _KIND_ORDER.index(kind) if kind in _KIND_ORDER else len(_KIND_ORDER)

    return sorted(ids, key=rank)  # stable: first-seen order within a kind


class Investigator:
    """Runs one investigation per `investigate()` call.

    `on_event(type, data)` (sync or async) receives, in order, for every step `"step.started"`
    `{index, tool, arguments, reason}` and `"step.finished"` `{StepRecord}`, then once
    `"diagnosis.checked"` `{ValidationReport}` when an answer was checked. A failing callback is
    logged and ignored: observers must not be able to stop or steer an investigation.

    `known_versions` (service -> versions it has run), when given, makes the checker refuse rollbacks
    to versions the service never ran; the caller takes it from trusted state, not from the model."""

    def __init__(
        self,
        model: ChatModel,
        tools: ToolClient,
        settings: Settings | None = None,
        on_event: EventCallback | None = None,
        *,
        known_versions: Mapping[str, set[str]] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.model = model
        self.tools = tools
        self.settings = settings or Settings()
        self.on_event = on_event
        self.known_versions = {k: set(v) for k, v in known_versions.items()} if known_versions is not None else None
        self._clock = clock
        self._capped = "num_predict" in inspect.signature(model.chat).parameters

    # ----------------------------------------------------------------------------------------------
    # Public entry point
    # ----------------------------------------------------------------------------------------------

    async def investigate(self, context: AlertContext) -> InvestigationResult:
        s = self.settings
        now = self._clock()
        run = _Run(
            started=now,
            deadline=now + s.max_wall_s,
            messages=[
                {"role": "system", "content": system_prompt(s.step_mode)},
                {"role": "user", "content": user_message(context, s)},
            ],
        )
        try:
            specs, validators = await self._load_tools()
        except _Stop as stop:
            return self._result(run, "error", stop.reason, error=stop.message)
        try:
            return await self._conduct(run, specs, validators)
        except _Stop as stop:
            message = stop.message
            if stop.reason == "token_budget":
                message = "The investigation ran out of its token budget before a diagnosis."
            elif stop.reason == "time_budget":
                message = "The investigation ran out of time before a diagnosis."
            return self._result(run, "error", stop.reason, error=message)
        except Exception as exc:  # noqa: BLE001 - fail closed with a safe message; the type is logged
            log.error("investigation failed", extra={"error_type": type(exc).__name__})
            return self._result(run, "error", "error", error="The investigation failed unexpectedly.")

    async def _conduct(self, run: _Run, specs: list[ToolSpec], validators: dict[str, Validator]) -> InvestigationResult:
        if self.settings.first_look:
            await self._first_look(run, validators)
        stopped_by = await self._steps(run, specs, validators)
        return await self._diagnose(run, stopped_by)

    # ----------------------------------------------------------------------------------------------
    # Tools
    # ----------------------------------------------------------------------------------------------

    async def _load_tools(self) -> tuple[list[ToolSpec], dict[str, Validator]]:
        try:
            listed = await self.tools.list_tools()
        except Exception as exc:  # noqa: BLE001 - any failure to list tools ends the run safely
            log.error("listing tools failed", extra={"error_type": type(exc).__name__})
            raise _Stop("error", "The investigation tools are unavailable.") from None
        specs: list[ToolSpec] = []
        validators: dict[str, Validator] = {}
        for spec in listed:
            if spec.name not in READ_ONLY_TOOLS or spec.name in validators:
                continue  # C-11: never offer the model anything but the read-only tools
            try:
                cls = validator_for(spec.input_schema)
                cls.check_schema(spec.input_schema)
            except SchemaError:
                log.warning("tool schema rejected", extra={"tool": spec.name})
                continue
            validators[spec.name] = cls(spec.input_schema)
            specs.append(spec)
        if not specs:
            raise _Stop("error", "No investigation tools are available.")
        return specs, validators

    async def _call_tool(self, run: _Run, name: str, arguments: dict[str, Any]) -> ToolCallOutcome:
        started = self._clock()
        limit = self.settings.tool_timeout_s + _TOOL_TIMEOUT_MARGIN_S
        remaining = run.deadline - started
        if remaining <= 0:
            raise _Stop("time_budget")
        try:
            async with asyncio.timeout(min(limit, remaining)):
                return await self.tools.call(name, arguments)
        except TimeoutError:
            if remaining <= limit:
                raise _Stop("time_budget") from None
            return ToolCallOutcome(ok=False, error="the tool did not answer in time", duration_ms=limit * 1000)
        except Exception as exc:  # noqa: BLE001 - a broken tool client is a failed call, not a crash
            log.warning("tool call raised", extra={"tool": name, "error_type": type(exc).__name__})
            return ToolCallOutcome(ok=False, error="the tool call failed", duration_ms=0.0)

    # ----------------------------------------------------------------------------------------------
    # Model
    # ----------------------------------------------------------------------------------------------

    def _check_budget(self, run: _Run) -> None:
        if run.tokens >= self.settings.max_total_tokens:
            raise _Stop("token_budget")
        if self._clock() >= run.deadline:
            raise _Stop("time_budget")

    def _answer_reserve(self, run: _Run) -> int:
        """Tokens kept back for the diagnosis and its one retry, so a long search still ends in an answer."""
        if run.last_prompt_tokens == 0:
            return 0
        need = 2 * (run.last_prompt_tokens + self.settings.num_predict_answer)
        return min(need, self.settings.max_total_tokens // 2)

    async def _chat(
        self,
        run: _Run,
        *,
        tools: list[dict[str, Any]] | None,
        fmt: dict[str, Any] | None,
        cap: int,
        note: str | None = None,
    ) -> ChatResult:
        self._check_budget(run)
        messages = [*run.messages, {"role": "user", "content": note}] if note else list(run.messages)
        remaining = run.deadline - self._clock()
        num_predict = max(1, min(cap, self.settings.max_total_tokens - run.tokens))
        try:
            async with asyncio.timeout(remaining):
                if self._capped:
                    call: Any = self.model.chat
                    result: ChatResult = await call(
                        messages, tools=tools, format=fmt, think=self.settings.think, num_predict=num_predict
                    )
                else:
                    result = await self.model.chat(messages, tools=tools, format=fmt, think=self.settings.think)
        except TimeoutError:
            run.model_calls += 1
            raise _Stop("time_budget") from None
        except ModelError as exc:
            run.model_calls += 1
            raise _Stop("error", exc.message) from None
        result.content = result.content.encode("utf-8", "replace").decode("utf-8")  # no lone surrogates
        run.model_calls += 1
        run.prompt_tokens += result.prompt_tokens
        run.last_prompt_tokens = result.prompt_tokens
        run.completion_tokens += result.completion_tokens
        return result

    def _choose(self, result: ChatResult) -> _Choice:
        if self.settings.step_mode == "native":
            if not result.tool_calls:
                return _Choice(FINAL_ANSWER_TOOL, {}, result.content.strip()[:REASON_CAP])
            call = result.tool_calls[0]
            name = call.get("name")
            return _Choice(
                name if isinstance(name, str) else None, call.get("arguments", {}), result.content.strip()[:REASON_CAP]
            )
        obj = _parse_object(result.content)
        if obj is None or not isinstance(obj.get("tool"), str):
            return _Choice(
                None,
                {},
                "",
                malformed='Your reply was not a JSON object {"reason": ..., "tool": ..., "arguments": {...}}. '
                "Reply with that object only.",
            )
        reason = obj.get("reason")
        return _Choice(obj["tool"][:100], obj.get("arguments", {}), str(reason)[:REASON_CAP] if reason else "")

    # ----------------------------------------------------------------------------------------------
    # Steps
    # ----------------------------------------------------------------------------------------------

    async def _emit(self, event: str, data: dict[str, Any]) -> None:
        if self.on_event is None:
            return
        try:
            out = self.on_event(event, data)
            if inspect.isawaitable(out):
                await out
        except Exception as exc:  # noqa: BLE001 - observers must not stop an investigation
            log.warning("event callback failed", extra={"event": event, "error_type": type(exc).__name__})

    async def _first_look(self, run: _Run, validators: dict[str, Validator]) -> None:
        """The two lookups every investigation starts with. They count against the tool budget and are
        recorded like the model's own calls, with no model time."""
        for tool in FIRST_LOOK:
            if tool not in validators or run.tool_calls >= self.settings.max_tool_calls:
                continue
            await self._look(run, tool, {}, FIRST_LOOK_REASON)

    async def _look(self, run: _Run, tool: str, args: dict[str, Any], reason: str) -> StepRecord:
        """A tool call decided by code, not by the model."""
        await self._emit("step.started", {"index": len(run.steps), "tool": tool, "arguments": args, "reason": reason})
        return await self._gather(run, _Planned(ChatResult(), tool, args, reason))

    @property
    def _planned_calls(self) -> int:
        """Tool calls the model may plan, the first look included."""
        return self.settings.max_tool_calls

    async def _steps(self, run: _Run, specs: list[ToolSpec], validators: dict[str, Validator]) -> StopReason:
        while True:
            planned = await self._plan(run, specs, validators)
            if isinstance(planned, str):
                return planned
            if planned is not None:
                await self._gather(run, planned)

    async def _plan(
        self, run: _Run, specs: list[ToolSpec], validators: dict[str, Validator]
    ) -> StopReason | _Planned | None:
        """One model step: a checked tool call, the reason to stop, or None when the step was refused."""
        s = self.settings
        self._check_budget(run)
        if run.tool_calls >= self._planned_calls:
            return "tool_budget"
        if run.loop_calls >= s.max_steps:
            return "step_budget"
        fmt = None
        if s.step_mode == "schema":
            fmt = next_step_schema(
                [spec.name for spec in specs],
                used={key.partition("|")[0] for key in run.executed},
                repeated=run.repeated,
                steps_left=min(s.max_steps - run.loop_calls, self._planned_calls - run.tool_calls),
            )
        if run.tokens + self._answer_reserve(run) >= s.max_total_tokens:
            return "token_budget"
        run.loop_calls += 1
        result = await self._chat(run, tools=ollama_tools(specs), fmt=fmt, cap=s.num_predict_step, note=run.note)
        return await self._check_step(run, result, validators)

    def _record(self, run: _Run, result: ChatResult, **fields: Any) -> StepRecord:
        return StepRecord(
            index=len(run.steps),
            model_ms=result.duration_ms,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            **fields,
        )

    async def _finish(self, run: _Run, record: StepRecord) -> None:
        run.steps.append(record)
        await self._emit("step.finished", record.model_dump(mode="json"))

    async def _check_step(
        self, run: _Run, result: ChatResult, validators: dict[str, Validator]
    ) -> Literal["answer"] | _Planned | None:
        """Check one model reply: "answer" when the model is ready, None when the step was refused."""
        choice = self._choose(result)
        index = len(run.steps)
        if choice.malformed is not None:
            await self._emit("step.started", {"index": index, "tool": None, "arguments": {}, "reason": ""})
            run.messages.append({"role": "assistant", "content": result.content[:1000]})
            run.messages.append({"role": "user", "content": choice.malformed})
            await self._finish(run, self._record(run, result, kind="invalid", ok=False, error=choice.malformed))
            return None
        tool = choice.tool or ""
        args: dict[str, Any] = choice.arguments if isinstance(choice.arguments, dict) else {}
        await self._emit("step.started", {"index": index, "tool": tool, "arguments": args, "reason": choice.reason})
        if tool == FINAL_ANSWER_TOOL:
            await self._finish(run, self._record(run, result, kind="final", tool=tool, reason=choice.reason))
            return "answer"
        error = self._invalid(tool, choice.arguments, validators)
        if error is not None:
            run.messages.append(_tool_request(tool, args, choice.reason))
            run.messages.append({"role": "tool", "tool_name": tool[:64], "content": f"error: {error}"})
            record = self._record(run, result, kind="invalid", tool=tool, arguments=args, reason=choice.reason)
            record.ok, record.error = False, error
            await self._finish(run, record)
            return None
        args = {k: v for k, v in args.items() if v is not None}
        if _call_key(tool, args) in run.executed:
            used = {k.partition("|")[0] for k in run.executed}
            unused = [name for name in validators if name not in used]
            hint = f" Tools you have not called yet: {', '.join(unused)}." if unused else ""
            error = (
                f"You already called {tool} with these arguments; its result is above. "
                f"Try a different tool or different arguments, or {FINAL_ANSWER_TOOL}.{hint}"
            )
            run.note = error  # not added to the history: a pile of repeats invites more repeats
            record = self._record(run, result, kind="duplicate", tool=tool, arguments=args, reason=choice.reason)
            record.ok, record.error = False, error
            run.repeated.add(tool)
            await self._finish(run, record)
            return None
        return _Planned(result, tool, args, choice.reason)

    async def _gather(self, run: _Run, planned: _Planned) -> StepRecord:
        """Make a checked tool call and add its result to the conversation."""
        run.repeated.clear()
        run.executed[_call_key(planned.tool, planned.arguments)] = None
        run.messages.append(_tool_request(planned.tool, planned.arguments, planned.reason))
        return await self._execute(run, planned.result, planned.tool, planned.arguments, planned.reason)

    def _invalid(self, tool: str, arguments: object, validators: dict[str, Validator]) -> str | None:
        if tool not in validators:
            return f"unknown tool {tool[:64]!r}; choose one of: {', '.join(validators)}, {FINAL_ANSWER_TOOL}"
        if not isinstance(arguments, dict):
            return "arguments must be a JSON object"
        args = {k: v for k, v in arguments.items() if v is not None}
        validator = validators[tool]
        known = validator.schema.get("properties", {}) if isinstance(validator.schema, dict) else {}
        unknown = [k for k in args if k not in known]
        if unknown:
            return f"unknown argument {unknown[0][:40]!r} for {tool}; known: {', '.join(known) or 'none'}"
        problems = []
        for err in validator.iter_errors(args):
            path = ".".join(str(p) for p in err.absolute_path) or "arguments"
            problems.append(f"{path}: {err.message}"[:200])
            if len(problems) >= MAX_ARG_ERRORS:
                break
        return "; ".join(problems) if problems else None

    async def _execute(self, run: _Run, result: ChatResult, tool: str, args: dict[str, Any], reason: str) -> StepRecord:
        base = self._record(run, result, kind="tool_call", tool=tool, arguments=args, reason=reason)
        try:
            outcome = await self._call_tool(run, tool, args)
        except _Stop:
            base.ok, base.error = False, "The investigation ran out of time during this tool call."
            run.tool_calls += 1
            await self._finish(run, base)
            raise
        run.tool_calls += 1
        payload = outcome.result if outcome.ok else None
        error = None if outcome.ok else (outcome.error or "the tool call failed")
        content = wrap_result(tool, model_view(tool, payload), error)
        ids = shown_ids(payload, content)
        for eid in ids:
            run.returned.setdefault(eid, None)
        if tool == "list_changes" and payload is not None:
            run.changes_read = True
            for service, seen in versions_in_changes(payload).items():
                known = run.versions.setdefault(service, [])
                known.extend(v for v in seen if v not in known)
        flags = [POSSIBLE_INJECTION] if scan_value(payload if payload is not None else error) else []
        raw = json.dumps(payload if payload is not None else {"error": error}, ensure_ascii=False)
        run.messages.append({"role": "tool", "tool_name": tool, "content": content})
        calls = [f"{name} {arguments}" for name, _, arguments in (key.partition("|") for key in run.executed)]
        run.note = progress_note([escape_angle(c[:200]) for c in calls])
        base.ok, base.error = outcome.ok, error
        base.evidence_ids, base.result, base.flags = ids, payload, flags
        base.result_preview = raw[:PREVIEW_CAP]
        base.tool_ms = outcome.duration_ms
        await self._finish(run, base)
        return base

    # ----------------------------------------------------------------------------------------------
    # Diagnosis
    # ----------------------------------------------------------------------------------------------

    async def _ask(self, run: _Run, request: str) -> CheckResult:
        """Ask for the diagnosis and check the answer in code."""
        run.messages.append({"role": "user", "content": request})
        fmt = diagnosis_schema(
            _ordered_ids(list(run.returned)), run.versions, possible_categories(run.returned, run.changes_read)
        )
        reply = await self._chat(run, tools=None, fmt=fmt, cap=self.settings.num_predict_answer)
        run.messages.append({"role": "assistant", "content": reply.content[:4000]})
        answer = _without_analysis(reply.content)
        if run.first_answer is None:
            run.first_answer = _parse_object(answer) or {"raw": answer[:2000]}
        return check_diagnosis(answer, returned_ids=set(run.returned), known_versions=self.known_versions)

    async def _answer(self, run: _Run) -> _Answer:
        """The diagnosis, with one corrective retry when it fails the checks."""
        try:
            first = await self._ask(run, diagnosis_request())
        except _Stop as stop:
            return _Answer(failed=stop)
        report = ValidationReport(
            ok=first.ok, retried=False, errors_first=first.errors, invalid_evidence_first=first.invalid_evidence
        )
        if first.ok:
            return _Answer(report, first.diagnosis)
        try:
            second = await self._ask(run, retry_request(first.errors, _ordered_ids(list(run.returned))))
        except _Stop as stop:
            return _Answer(report, failed=stop)
        report.retried, report.ok, report.errors_retry = True, second.ok, second.errors
        return _Answer(report, second.diagnosis if second.ok else None)

    async def _diagnose(self, run: _Run, stopped_by: StopReason) -> InvestigationResult:
        return await self._report(run, stopped_by, await self._answer(run))

    async def _report(self, run: _Run, stopped_by: StopReason, answer: _Answer) -> InvestigationResult:
        report, stop = answer.report, answer.failed
        if report is None:  # there was no first answer to check
            reason, message = (stop.reason, stop.message) if stop else ("error", None)
            return self._result(run, "error", reason, error=message or "The model did not give a diagnosis.")
        await self._emit("diagnosis.checked", report.model_dump(mode="json"))
        if stop is not None:
            if stop.reason == "error":
                return self._result(run, "error", "error", report, error=stop.message)
            return self._result(run, "invalid", stop.reason, report)
        if answer.diagnosis is None:
            return self._result(run, "invalid", stopped_by, report)
        return self._result(run, "diagnosed", stopped_by, report, answer.diagnosis)

    def _result(
        self,
        run: _Run,
        status: Literal["diagnosed", "invalid", "error"],
        stopped_by: StopReason,
        validation: ValidationReport | None = None,
        diagnosis: Diagnosis | None = None,
        error: str | None = None,
    ) -> InvestigationResult:
        return InvestigationResult(
            status=status,
            diagnosis=diagnosis if status == "diagnosed" else None,
            first_answer=run.first_answer,
            validation=validation or ValidationReport(ok=False, retried=False),
            steps=run.steps,
            returned_ids=list(run.returned),
            tool_calls=run.tool_calls,
            model_calls=run.model_calls,
            prompt_tokens=run.prompt_tokens,
            completion_tokens=run.completion_tokens,
            wall_ms=round((self._clock() - run.started) * 1000, 1),
            model=self.model.name,
            think=self.settings.think,
            step_mode=self.settings.step_mode,
            stopped_by=stopped_by,
            error=error,
        )


def investigator_class(settings: Settings) -> type[Investigator]:
    """The loop of this module or the graph, as configured. The graph is imported only when it is used."""
    if settings.agent == "graph":
        from nightshift.agent.graph import GraphInvestigator

        return GraphInvestigator
    return Investigator


__all__ = ["EventCallback", "Investigator", "investigator_class", "ollama_tools", "wrap_result"]
