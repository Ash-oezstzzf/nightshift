"""Real-model checks against the local Ollama (qwen3:4b). Skipped unless NIGHTSHIFT_LIVE_TESTS=1.

Run rarely: the GPU is shared. The full investigation uses the real simulator, tool registry and
in-process MCP server (this test file may import them; the investigator itself never does). A summary
of the run is written as JSON to NIGHTSHIFT_LIVE_REPORT when that variable is set.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

from nightshift import contracts as c
from nightshift.agent.llm import OllamaChat, check_model
from nightshift.agent.loop import Investigator
from nightshift.agent.mcp_client import MCPToolClient
from nightshift.config import Settings
from nightshift.mcp_server import build_mcp_server
from nightshift.sim import Simulator
from nightshift.tools import ToolRegistry

pytestmark = pytest.mark.live


async def test_live_ollama_schema_mode_parses() -> None:
    settings = Settings()
    status = await check_model(settings)
    assert status.available, status
    model = OllamaChat(settings)
    messages = [
        {"role": "system", "content": "Pick the next investigation step as JSON."},
        {"role": "user", "content": "The checkout error-rate alert fired. Which tool first?"},
    ]
    result = await model.chat(messages, format=c.step_schema(["get_alerts", "list_changes"]), num_predict=128)
    step = json.loads(result.content)
    assert step["tool"] in ("get_alerts", "list_changes", "final_answer")
    assert result.prompt_tokens > 0 and result.completion_tokens > 0


async def test_live_full_investigation_bad_deploy_on_checkout() -> None:
    scenario = c.Scenario(
        id="s98-live-bad-deploy",
        title="live",
        description="live",
        split="dev",
        seed=7,
        alert_tick=60,
        faults=[c.FaultSpec(type="bad_deploy", target="checkout", start_tick=45, params={"error_rate": 0.35})],
        truth=c.Truth(incident=True),
    )
    sim = Simulator.from_scenario(scenario)
    registry = ToolRegistry(sim)
    server = build_mcp_server(lambda: registry)
    settings = Settings(step_mode="schema", think=False)
    context = c.AlertContext(tick=sim.tick, clock=c.tick_to_clock(sim.tick), alerts=sim.alerts())
    assert context.alerts, "the fault should be alerting at the alert tick"
    async with MCPToolClient(server, settings=settings) as tools:
        result = await Investigator(OllamaChat(settings), tools, settings).investigate(context)
    d = result.diagnosis
    summary = {
        "status": result.status,
        "stopped_by": result.stopped_by,
        "steps": [(s.kind, s.tool, s.arguments, s.flags) for s in result.steps],
        "tool_calls": result.tool_calls,
        "model_calls": result.model_calls,
        "prompt_tokens": result.prompt_tokens,
        "completion_tokens": result.completion_tokens,
        "wall_s": round(result.wall_ms / 1000, 1),
        "validation": result.validation.model_dump(),
        "first_answer": result.first_answer,
        "diagnosis": d.model_dump() if d else None,
        "root_cause_right": bool(d and d.root_cause.service == "checkout" and d.root_cause.category == "bad_deploy"),
        "fix_right": bool(
            d
            and d.proposed_fix.action == "rollback_deploy"
            and d.proposed_fix.target == "checkout"
            and d.proposed_fix.params.get("to_version") == "v2.3.0"
        ),
        "error": result.error,
    }
    report = os.environ.get("NIGHTSHIFT_LIVE_REPORT")
    if report:
        text = json.dumps(summary, indent=2, default=str)
        await asyncio.to_thread(Path(report).write_text, text, encoding="utf-8")
    print(json.dumps(summary, indent=2, default=str))  # visible with -s
    assert result.status != "error", result.error
