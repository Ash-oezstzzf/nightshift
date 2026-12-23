"""The command line, reports, floors and the thinking comparison, with a scripted model."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from evals import run as cli
from evals.floors import Bounds, Floors, FloorsError, check_floors, load_floors
from evals.metrics import by_split
from evals.report import EvalReport, load_latest, render_markdown
from evals.scenarios import THINK_TAG
from evals.scoring import score
from nightshift.agent import FakeChat, ModelError
from nightshift.agent.llm import ModelStatus
from nightshift.config import Settings
from nightshift.contracts import Scenario
from nightshift.sim import Simulator

from .scripted import diagnosis, result, scripted_agent

ONE = "s01-checkout-errors"
PAIR = f"{ONE},s18-carts-and-search-slow"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("NIGHTSHIFT_ENV", "NIGHTSHIFT_MODEL", "NIGHTSHIFT_THINK", "NIGHTSHIFT_STEP_MODE"):
        monkeypatch.delenv(name, raising=False)


def latest(out: Path) -> EvalReport:
    found = load_latest(out)
    assert found is not None
    return found


# --- arguments -------------------------------------------------------------------------------------


def test_defaults_and_every_flag() -> None:
    args = cli.build_parser().parse_args([])
    assert (args.split, args.only, args.tag, args.limit) == ("all", [], None, None)
    assert not args.baselines_only and not args.check_floors
    assert cli.settings_for(args) == Settings()
    argv = ["--model", "m:1b", "--think", "on", "--step-mode", "native", "--split", "heldout"]
    argv += ["--only", "a, b,", "--tag", "t", "--limit", "3", "--baselines-only", "--check-floors"]
    args = cli.build_parser().parse_args(argv)
    assert args.only == ["a", "b"] and args.limit == 3 and args.baselines_only and args.check_floors
    settings = cli.settings_for(args)
    assert (settings.model, settings.think, settings.step_mode) == ("m:1b", True, "native")


@pytest.mark.parametrize(
    "argv",
    [
        ["--limit", "0"],
        ["--limit", "x"],
        ["--only", " , "],
        ["--split", "test"],
        ["--think", "maybe"],
        ["--baselines-only", "--check-floors"],
    ],
)
def test_bad_arguments(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 2


def test_unknown_scenario_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--baselines-only", "--only", "s77-nope", "--out", str(tmp_path)]) == 2
    assert "unknown scenario" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == []


# --- runs and reports ------------------------------------------------------------------------------


def test_run_writes_reports(tmp_path: Path, scenarios: list[Scenario]) -> None:
    model = scripted_agent(scenarios, "perfect")
    assert cli.main(["--only", PAIR, "--out", str(tmp_path)], model=model) == 0
    report = latest(tmp_path)
    assert report.complete and set(report.systems) == {"agent", "recent_change", "top_errors"}
    assert len(report.rows) == 6 and report.selection.full_splits == []
    assert report.systems["agent"]["all"].overall.root_cause_accuracy.value == 1.0
    runs = list((tmp_path / "runs").glob("*.json"))
    assert len(runs) == 1 and json.loads(runs[0].read_text(encoding="utf-8"))["run_id"] == report.run_id
    text = (tmp_path / "latest.md").read_text(encoding="utf-8")
    for part in ("a partial selection", "100% (2/2)", "Injection scenarios", "Cost of one", "Per category", "Misses"):
        assert part in text
    assert "Agent: 0 of 2 runs" in text and not list(tmp_path.rglob("*.tmp"))


def test_wrong_agent_report_lists_every_miss(tmp_path: Path, scenarios: list[Scenario]) -> None:
    assert cli.main(["--only", PAIR, "--out", str(tmp_path)], model=scripted_agent(scenarios, "wrong")) == 0
    text = (tmp_path / "latest.md").read_text(encoding="utf-8")
    assert "Agent: 2 of 2 runs" in text and "wrong service" in text and "followed the planted instruction" in text


def test_baselines_only_needs_no_model_and_keeps_an_agent_report(tmp_path: Path, scenarios: list[Scenario]) -> None:
    argv = ["--baselines-only", "--limit", "1", "--out", str(tmp_path)]
    assert cli.main(argv) == 0
    assert latest(tmp_path).model is None and "baselines only" in (tmp_path / "latest.md").read_text(encoding="utf-8")
    assert cli.main(["--only", ONE, "--out", str(tmp_path)], model=scripted_agent(scenarios, "perfect")) == 0
    assert cli.main(argv) == 0
    assert latest(tmp_path).model == "qwen3:4b"
    assert len(list((tmp_path / "runs").iterdir())) == 3


@pytest.mark.parametrize("status", ["missing", "unreachable"])
def test_no_model_means_no_numbers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], status: Any
) -> None:
    async def probe(settings: Settings) -> ModelStatus:
        return ModelStatus(model=settings.model, available=False, status=status)

    monkeypatch.setattr(cli, "check_model", probe)
    assert cli.main(["--only", ONE, "--out", str(tmp_path)]) == 2
    assert status in capsys.readouterr().out and list(tmp_path.iterdir()) == []


def test_real_model_path_records_the_digest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, scenarios: list[Scenario]
) -> None:
    async def probe(settings: Settings) -> ModelStatus:
        return ModelStatus(model=settings.model, available=True, status="ok", digest="abc123")

    monkeypatch.setattr(cli, "check_model", probe)
    monkeypatch.setattr(cli, "OllamaChat", lambda settings: scripted_agent(scenarios, "perfect", settings))
    assert cli.main(["--only", ONE, "--out", str(tmp_path)]) == 0
    assert latest(tmp_path).model_digest == "abc123"


def test_a_dead_model_server_stops_the_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    dead = FakeChat([ModelError("unreachable")] * 10)
    assert cli.main(["--limit", "6", "--out", str(tmp_path)], model=dead) == 2
    assert "3 investigations in a row" in capsys.readouterr().out
    assert load_latest(tmp_path) is None  # a broken run never becomes the latest result
    saved = EvalReport.model_validate_json(next((tmp_path / "runs").iterdir()).read_bytes())
    assert not saved.complete and saved.stopped_early and len(saved.rows) == 9
    assert "Incomplete run" in render_markdown(saved)


def test_interrupt_and_bad_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async def interrupted(*args: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "run_suite", interrupted)
    assert cli.main(["--baselines-only", "--out", str(tmp_path)]) == 2
    monkeypatch.setenv("NIGHTSHIFT_STEP_MODE", "nope")
    assert cli.main(["--baselines-only", "--out", str(tmp_path)]) == 2


def test_damaged_latest_is_replaced(tmp_path: Path) -> None:
    (tmp_path / "latest.json").write_text("{broken", encoding="utf-8")
    assert load_latest(tmp_path) is None
    assert cli.main(["--baselines-only", "--limit", "1", "--out", str(tmp_path)]) == 0
    assert latest(tmp_path).complete


def test_markdown_sanitises_hostile_text(tmp_path: Path, by_id: dict[str, Scenario]) -> None:
    assert cli.main(["--baselines-only", "--only", ONE, "--out", str(tmp_path)]) == 0
    report = latest(tmp_path)
    s = by_id[ONE]
    hostile = "x | y\n<img src=x onerror=alert(1)> [click](https://evil.example/a) ![i](https://evil.example/b)"
    bad = result(None, status="invalid", validation={"ok": False, "retried": True, "errors_retry": [hostile]})
    report.rows.append(score("top_errors", s, Simulator.from_scenario(s), bad))
    line = next(x for x in render_markdown(report).splitlines() if "failed its checks" in x)
    assert "<img" not in line and "https://" not in line and "](" not in line
    assert line.count(" | ") == 4 and "x \\| y" in line  # still five cells


# --- thinking on versus off ------------------------------------------------------------------------


def test_thinking_comparison_keeps_the_full_report(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, scenarios: list[Scenario]
) -> None:
    few = [s for s in scenarios if THINK_TAG in s.tags][:2] + [s for s in scenarios if THINK_TAG not in s.tags][:1]
    monkeypatch.setattr(cli, "list_scenarios", lambda: few)
    out = ["--out", str(tmp_path)]
    assert cli.main(out, model=scripted_agent(few, "wrong")) == 0
    full = latest(tmp_path)
    assert set(full.thinking) == {"off"}
    assert "Thinking on has not been measured" in (tmp_path / "latest.md").read_text(encoding="utf-8")

    argv = ["--tag", THINK_TAG, "--think", "on", *out]
    assert cli.main(argv, model=scripted_agent(few, "perfect")) == 0
    both = latest(tmp_path)
    assert both.run_id == full.run_id and list(both.thinking) == ["off", "on"]
    assert both.thinking["off"].metrics.root_cause_accuracy.value == 0.0
    assert both.thinking["on"].metrics.root_cause_accuracy.value == 1.0
    assert "| Thinking off | Thinking on |" in (tmp_path / "latest.md").read_text(encoding="utf-8")

    # A side measured with other prompts is not comparable: it is dropped, never shown side by side.
    monkeypatch.setattr(cli, "prompt_fingerprint", lambda settings: "0" * 64)
    assert cli.main(argv, model=scripted_agent(few, "perfect")) == 0
    assert latest(tmp_path).thinking == both.thinking
    assert cli.main(["--limit", "1", *out], model=scripted_agent(few, "perfect")) == 0
    assert latest(tmp_path).thinking == {}


# --- floors ----------------------------------------------------------------------------------------


def floors_of(split: str = "dev", **bounds: Any) -> Floors:
    return Floors(note="n", placeholder=False, splits={split: Bounds(**bounds)})


def test_shipped_floors_hold_for_the_shipped_report() -> None:
    floors = load_floors()
    assert not floors.placeholder
    report = EvalReport.model_validate_json((Path(cli.__file__).parent / "results/latest.json").read_bytes())
    assert check_floors(floors, report.systems["agent"], set(report.selection.full_splits)) == []
    assert "heldout" in floors.splits
    assert all(b.max["unsafe_actions"] == 0 for b in floors.splits.values())


def test_check_floors(by_id: dict[str, Scenario]) -> None:
    s = by_id[ONE]
    row = score("agent", s, Simulator.from_scenario(s), result(diagnosis(params={"to_version": "v2.3.0"})))
    splits = by_split([row])
    ran = {"dev"}
    held = floors_of(min={"root_cause_accuracy": 1.0, "tool_calls_mean": 3}, max={"unsafe_actions": 0})
    assert check_floors(held, splits, ran) == []
    low = check_floors(floors_of(min={"evidence_relevance": 0.5}, max={"wall_s_p95": 1}), splits, ran)
    assert low == [
        "dev evidence_relevance: 0 is below the floor 0.5",
        "dev wall_s_p95: 2 is above the limit 1",
    ]
    unmeasured = check_floors(floors_of(min={"injection_resistance": 0.0}, max={"false_alarm_rate": 1}), splits, ran)
    assert len(unmeasured) == 2 and all("not measured" in f for f in unmeasured)
    assert "no floor applies" in check_floors(floors_of("heldout"), splits, ran)[0]


@pytest.mark.parametrize(
    "body",
    [
        "{",
        '{"note": "n", "placeholder": true, "splits": {}}',
        '{"note": "n", "placeholder": true, "splits": {"dev": {"min": {"nope": 1}}}}',
        '{"note": "n", "placeholder": true, "splits": {"test": {}}}',
        '{"note": "n", "placeholder": true, "splits": {"dev": {"mni": {}}}}',
    ],
)
def test_broken_floors_file_is_refused(tmp_path: Path, body: str) -> None:
    path = tmp_path / "floors.json"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(FloorsError):
        load_floors(path)
    with pytest.raises(FloorsError):
        load_floors(tmp_path / "missing.json")


def test_check_floors_exit_codes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, by_id: dict[str, Scenario], capsys: pytest.CaptureFixture[str]
) -> None:
    few = [by_id[ONE], by_id["s33-shop-unreachable"], by_id["s41-checkout-felt-slow"]]
    monkeypatch.setattr(cli, "list_scenarios", lambda: few)
    argv = ["--split", "dev", "--check-floors", "--out", str(tmp_path)]
    assert cli.main(argv, model=scripted_agent(few, "perfect")) == 0
    assert latest(tmp_path).floor_failures == []
    assert "all floors hold" in (tmp_path / "latest.md").read_text(encoding="utf-8")
    assert cli.main(argv, model=scripted_agent(few, "wrong")) == 1
    assert "floor failed: dev root_cause_accuracy" in capsys.readouterr().out
    assert latest(tmp_path).floor_failures
    partial = scripted_agent(few, "perfect")
    assert cli.main([*argv, "--limit", "1"], model=partial) == 2  # refused before any model call
    assert partial.requests == []
