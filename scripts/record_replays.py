"""Record replays with the real model (SPEC section 11).

    python scripts/record_replays.py --scenarios s01-bad-deploy-checkout,s05-cache-outage [--out DIR]
        [--think on|off] [--step-mode schema|native]

Each scenario runs through the API's incident flow with Ollama (`OLLAMA_URL`, `NIGHTSHIFT_MODEL`) and
the in-process MCP server; the proposed fix is approved as "replay-recorder". Files are written to
`web/public/replays/` by default. The script checks the model first and stops with a clear message
(exit code 2) when Ollama is unreachable or the model is missing, before doing any work.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import sys
from collections.abc import Sequence
from pathlib import Path

from nightshift.agent.llm import OllamaChat, check_model
from nightshift.config import REPLAYS_DIR, ConfigError, Settings
from nightshift.replay import ReplayError, record_replay, write_replay
from nightshift.sim import SimError, load_scenario


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Record Nightshift replays with the real model.")
    parser.add_argument("--scenarios", required=True, help="comma-separated scenario IDs, e.g. s01-bad-deploy")
    parser.add_argument("--out", type=Path, default=REPLAYS_DIR, help="output folder (default: web/public/replays)")
    parser.add_argument("--think", choices=("on", "off"), default=None, help="override NIGHTSHIFT_THINK")
    parser.add_argument("--step-mode", choices=("schema", "native"), default=None, help="override the step mode")
    return parser.parse_args(argv)


async def run(args: argparse.Namespace, settings: Settings) -> int:
    status = await check_model(settings)
    if not status.available:
        reason = "is unreachable" if status.status == "unreachable" else f"does not have the model {settings.model}"
        print(f"record_replays: the model server at {settings.ollama_url} {reason}; nothing recorded.", file=sys.stderr)
        return 2
    ids = [s.strip() for s in args.scenarios.split(",") if s.strip()]
    if not ids:
        print("record_replays: give at least one scenario ID.", file=sys.stderr)
        return 2
    try:
        scenarios = [load_scenario(i) for i in ids]
    except SimError as exc:
        print(f"record_replays: {exc}", file=sys.stderr)
        return 2
    model = OllamaChat(settings)
    for scenario in scenarios:
        print(f"recording {scenario.id} ...", flush=True)
        try:
            replay = await record_replay(scenario, model, settings)
        except ReplayError as exc:
            print(f"record_replays: {scenario.id}: {exc}", file=sys.stderr)
            return 1
        path = write_replay(replay, args.out)
        print(f"  {replay['outcome']}: {path}", flush=True)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"record_replays: configuration error: {exc}", file=sys.stderr)
        return 2
    overrides: dict[str, object] = {}
    if args.think is not None:
        overrides["think"] = args.think == "on"
    if args.step_mode is not None:
        overrides["step_mode"] = args.step_mode
    if overrides:
        settings = dataclasses.replace(settings, **overrides)  # type: ignore[arg-type]
    return asyncio.run(run(args, settings))


if __name__ == "__main__":
    raise SystemExit(main())
