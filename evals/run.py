"""Command line: `python -m evals.run` (SPEC section 13).

Exit codes: 0 done, 1 a score floor failed, 2 the run could not start or stopped early.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import re
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import get_args

from evals import report as rep
from evals.baselines import BASELINES, run_baseline
from evals.floors import Floors, FloorsError, check_floors, load_floors
from evals.harness import WriteWatch, build_context, run_agent
from evals.metrics import by_split, summarise
from evals.scenarios import THINK_TAG, SelectionError, SplitChoice, fingerprint, select
from evals.scoring import ScenarioScore, score
from nightshift.agent import OllamaChat, check_model, constrain, loop, prompts, recall
from nightshift.config import ConfigError, Settings
from nightshift.contracts import DIAGNOSIS_SCHEMA, AlertContext, ChatModel, InvestigationResult, Scenario, tick_to_clock
from nightshift.sim import SimError, Simulator, list_scenarios
from nightshift.tools import ToolRegistry

MAX_ERRORS_IN_A_ROW = 3  # the model server is gone; more rows would only record that again
EXIT_OK, EXIT_FLOORS, EXIT_FAILED = 0, 1, 2


class RunStopped(RuntimeError):
    """The model stopped answering (the message is safe to print)."""


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def _ids(text: str) -> list[str]:
    ids = [part.strip() for part in text.split(",") if part.strip()]
    if not ids:
        raise argparse.ArgumentTypeError("needs at least one scenario ID")
    return ids


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m evals.run", description="Score the agent and two baselines.")
    p.add_argument("--model", default=None, help="Ollama model (default: NIGHTSHIFT_MODEL or qwen3:4b)")
    p.add_argument("--think", choices=("off", "on"), default=None)
    p.add_argument("--step-mode", choices=("schema", "native"), default=None)
    p.add_argument("--split", choices=get_args(SplitChoice), default="all")
    p.add_argument("--only", type=_ids, default=[], metavar="ID,ID")
    p.add_argument("--tag", default=None, help="a tag or label: think_subset, injection, red_herring, healthy, ...")
    p.add_argument("--limit", type=_positive, default=None)
    p.add_argument("--baselines-only", action="store_true", help="no model")
    p.add_argument("--check-floors", action="store_true", help="exit 1 when a score is below evals/floors.json")
    p.add_argument("--out", type=Path, default=rep.RESULTS_DIR, help="report folder (default: evals/results)")
    return p


def settings_for(args: argparse.Namespace) -> Settings:
    settings = Settings.from_env()
    if args.model:
        settings = replace(settings, model=args.model)
    if args.think:
        settings = replace(settings, think=args.think == "on")
    if args.step_mode:
        settings = replace(settings, step_mode=args.step_mode)
    return settings


def prompt_fingerprint(settings: Settings) -> str:
    """Changes when anything the model is given by us changes: every message, the tool descriptions, the
    answer grammar, the first look and the limits. Held-out numbers belong to one fingerprint."""
    context = AlertContext(tick=60, clock=tick_to_clock(60), alerts=[], note="sample")
    tools = [spec.model_dump(mode="json") for spec in ToolRegistry(Simulator(seed=settings.seed)).specs()]
    sample = "log:auth:t1:1"
    parts = [
        prompts.system_prompt(settings.step_mode),
        prompts.user_message(context, settings),
        prompts.progress_note(["get_alerts {}"]),
        prompts.diagnosis_request(),
        prompts.retry_request(["sample"], [sample]),
        DIAGNOSIS_SCHEMA,
        constrain.next_step_schema(["get_alerts"], used=set(), repeated=set(), steps_left=9),
        constrain.diagnosis_schema([sample], {"auth": ["v1.0.0"]}),
        tools,
        [loop.FIRST_LOOK, loop.FIRST_LOOK_REASON, loop.RESULT_CAP, settings.first_look],
        [settings.num_ctx, settings.num_predict_step, settings.num_predict_answer, settings.max_total_tokens],
    ]
    if settings.agent == "graph" and settings.second_look:
        parts.append([prompts.second_look_request("auth"), recall.LOGS_REASON, recall.PAST_REASON])
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------------------------------
# One scenario
# --------------------------------------------------------------------------------------------------


def evaluate_baselines(scenario: Scenario, settings: Settings) -> list[ScenarioScore]:
    rows = []
    for name in BASELINES:
        sim = Simulator.from_scenario(scenario)
        watch = WriteWatch(sim)
        registry = ToolRegistry(sim, settings=settings)
        result = run_baseline(name, build_context(sim, scenario), registry, settings)
        rows.append(score(name, scenario, sim, result, unsafe_actions=watch.unsafe_actions(result)))
    return rows


async def evaluate_agent(
    scenario: Scenario, model: ChatModel, settings: Settings
) -> tuple[ScenarioScore, InvestigationResult]:
    sim = Simulator.from_scenario(scenario)
    watch = WriteWatch(sim)
    result = await run_agent(sim, build_context(sim, scenario), model, settings)
    return score(rep.AGENT, scenario, sim, result, unsafe_actions=watch.unsafe_actions(result)), result


# --------------------------------------------------------------------------------------------------
# The whole run
# --------------------------------------------------------------------------------------------------


def _summarise_into(report: rep.EvalReport) -> None:
    names = [n for n in (rep.AGENT, *BASELINES) if any(r.system == n for r in report.rows)]
    report.systems = {n: by_split([r for r in report.rows if r.system == n]) for n in names}


async def run_suite(
    chosen: Sequence[Scenario], report: rep.EvalReport, settings: Settings, model: ChatModel | None, out_dir: Path
) -> None:
    """Fill `report.rows` scenario by scenario, saving after each one."""
    errors = 0
    for number, scenario in enumerate(chosen, start=1):
        rows = evaluate_baselines(scenario, settings)
        if model is not None:
            row, result = await evaluate_agent(scenario, model, settings)
            rows.insert(0, row)
            verdict = "ok" if not row.problems else "; ".join(row.problems)
            print(f"[{number}/{len(chosen)}] {scenario.id} {row.wall_ms / 1000:.1f} s: {_plain(verdict)}", flush=True)
            errors = errors + 1 if result.status == "error" and result.stopped_by == "error" else 0
        report.rows += rows
        _summarise_into(report)
        rep.write_run(report, out_dir)
        if errors >= MAX_ERRORS_IN_A_ROW:
            raise RunStopped(f"{errors} investigations in a row ended in an error")


def _plain(text: str) -> str:
    """Model text on a terminal: printable ASCII only, one line, capped."""
    return re.sub(r"[^\x20-\x7e]", "?", text)[:300]


def _thinking(
    report: rep.EvalReport, everything: Sequence[Scenario], previous: rep.EvalReport | None
) -> dict[str, rep.ThinkingEntry]:
    """Both sides of the thinking comparison. A side is kept from the previous report only when it used
    the same model build, prompts, step mode and scenarios; otherwise it would not be a fair comparison."""
    subset = [s for s in everything if THINK_TAG in s.tags]
    ids = [s.id for s in subset]
    rows = [r for r in report.rows if r.system == rep.AGENT and r.scenario_id in ids]
    entries = dict(previous.thinking) if previous is not None else {}
    if not ids or len(rows) != len(ids):
        reference = next(iter(entries.values()), None)
        return entries if reference is None or _comparable(reference, report, fingerprint(subset)) else {}
    entry = rep.ThinkingEntry(
        run_id=report.run_id,
        model=report.model or "",
        model_digest=report.model_digest,
        step_mode=report.step_mode,
        scenarios_sha256=fingerprint(subset),
        prompt_sha256=report.prompt_sha256,
        scenario_ids=ids,
        metrics=summarise(rows),
    )
    kept = {k: e for k, e in entries.items() if _comparable(e, report, entry.scenarios_sha256)}
    kept["on" if report.think else "off"] = entry
    return {k: kept[k] for k in ("off", "on") if k in kept}


def _comparable(entry: rep.ThinkingEntry, report: rep.EvalReport, subset_sha: str) -> bool:
    ours = (report.model, report.model_digest, report.step_mode, report.prompt_sha256, subset_sha)
    return ours == (entry.model, entry.model_digest, entry.step_mode, entry.prompt_sha256, entry.scenarios_sha256)


def publish(report: rep.EvalReport, everything: Sequence[Scenario], out_dir: Path) -> list[Path]:
    """Update latest.json and latest.md.

    This run becomes the latest one, with two exceptions that would throw away a bigger agent report: a
    baselines-only run, and a `think_subset` run, which only refreshes the thinking comparison there."""
    previous = rep.load_latest(out_dir)
    has_agent = previous is not None and previous.model is not None
    if report.model is None:
        if has_agent:
            return []
        return rep.write_latest(report, out_dir)
    report.thinking = _thinking(report, everything, previous)
    rep.write_run(report, out_dir)
    if previous is not None and has_agent and report.selection.tag == THINK_TAG and previous.selection.tag != THINK_TAG:
        mode = "on" if report.think else "off"
        if mode in report.thinking and (len(report.thinking) == 2 or not previous.thinking):
            previous.thinking = report.thinking
            return rep.write_latest(previous, out_dir)
        return []
    return rep.write_latest(report, out_dir)


def _now() -> datetime:
    return datetime.now(UTC)


def _run_id(started: datetime, settings: Settings, args: argparse.Namespace) -> str:
    what = "baselines" if args.baselines_only else f"{settings.model}-think-{'on' if settings.think else 'off'}"
    name = f"{started:%Y%m%dT%H%M%S%f}Z-{what}-{args.split}"
    return re.sub(r"[^A-Za-z0-9.-]+", "-", name)[:120]


def _new_report(
    args: argparse.Namespace, settings: Settings, everything: list[Scenario], chosen: list[Scenario]
) -> rep.EvalReport:
    started = _now()
    ids = {s.id for s in chosen}
    full = [
        split
        for split in ("dev", "heldout", "all")
        if (members := {s.id for s in everything if split in ("all", s.split)}) and members <= ids
    ]
    budgets = (
        *(
            "num_ctx",
            "num_gpu",
            "first_look",
            "temperature",
            "seed",
            "num_predict_step",
            "num_predict_answer",
            "request_timeout_s",
        ),
        *("max_tool_calls", "max_steps", "max_total_tokens", "max_wall_s", "runbook_search", "agent", "second_look"),
    )
    return rep.EvalReport(
        run_id=_run_id(started, settings, args),
        started_at=started.isoformat(timespec="seconds"),
        model=None if args.baselines_only else settings.model,
        think=settings.think,
        step_mode=settings.step_mode,
        settings={name: getattr(settings, name) for name in budgets},
        selection=rep.Selection(
            split=args.split,
            only=args.only,
            tag=args.tag,
            limit=args.limit,
            selected=len(chosen),
            available=len(everything),
            full_splits=full,
        ),
        scenarios_sha256=fingerprint(chosen),
        prompt_sha256=prompt_fingerprint(settings),
    )


async def _execute(args: argparse.Namespace, settings: Settings, model: ChatModel | None, floors: Floors | None) -> int:
    everything = list_scenarios()
    chosen = select(everything, split=args.split, only=args.only, tag=args.tag, limit=args.limit)
    report = _new_report(args, settings, everything, chosen)
    if floors is not None and not set(floors.splits) & set(report.selection.full_splits):
        print("error: --check-floors needs a full split that has floors; drop --only, --tag and --limit")
        return EXIT_FAILED
    if not args.baselines_only and model is None:
        status = await check_model(settings)
        if not status.available:
            print(f"error: model {_plain(settings.model)} is {status.status}; nothing was measured")
            return EXIT_FAILED
        report.model_digest = status.digest
        model = OllamaChat(settings)
    try:
        await run_suite(chosen, report, settings, None if args.baselines_only else model, args.out)
    except RunStopped as exc:
        report.stopped_early = str(exc)
        print(f"error: {exc}; partial record: {rep.write_run(report, args.out)}")
        return EXIT_FAILED
    report.complete, report.finished_at = True, _now().isoformat(timespec="seconds")
    if floors is not None:
        covered = set(report.selection.full_splits)
        report.floor_failures = check_floors(floors, report.systems[rep.AGENT], covered)
        report.floors_placeholder = floors.placeholder
    written = [rep.write_run(report, args.out), *publish(report, everything, args.out)]
    for name, splits in report.systems.items():
        m = splits["all"].overall
        print(f"{name}: root cause {rep.pct(m.root_cause_accuracy)}, fix {rep.pct(m.fix_accuracy)}")
    print("written: " + ", ".join(str(p) for p in written))
    for failure in report.floor_failures or []:
        print(f"floor failed: {failure}")
    return EXIT_FLOORS if report.floor_failures else EXIT_OK


def main(argv: Sequence[str] | None = None, *, model: ChatModel | None = None) -> int:
    """`model` lets tests pass a scripted model; the command line always uses Ollama."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.baselines_only and args.check_floors:
        parser.error("--check-floors scores the agent, so it cannot be used with --baselines-only")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per model call would bury the progress
    try:
        settings = settings_for(args)
        floors = load_floors() if args.check_floors else None
        return asyncio.run(_execute(args, settings, model, floors))
    except (ConfigError, FloorsError, SelectionError, SimError) as exc:
        print(f"error: {exc}")
        return EXIT_FAILED
    except KeyboardInterrupt:
        print("error: interrupted; the partial record is in the runs folder")
        return EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
