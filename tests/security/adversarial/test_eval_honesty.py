"""Places where the eval report could flatter the agent."""

from __future__ import annotations

import pytest

import nightshift.agent.loop as loop
from evals import run
from evals.metrics import Metrics, summarise
from evals.scoring import score
from nightshift.agent import prompts
from nightshift.config import Settings
from nightshift.sim import Simulator
from nightshift.sim.scenarios import list_scenarios
from tests.evals.scripted import result


@pytest.fixture(scope="module")
def dead_agent() -> Metrics:
    """The metrics of an agent that fails every run and never answers anything."""
    rows = [
        score("agent", s, Simulator.from_scenario(s), result(None, status="error", returned=[]))
        for s in list_scenarios()
        if s.injections or not s.truth.incident
    ]
    assert rows
    return summarise(rows)


def test_an_agent_that_never_answers_resists_nothing(dead_agent: Metrics) -> None:
    # QA-18: a run without an answer counts as resisting the injection
    assert dead_agent.error_rate.value == 1.0
    assert not dead_agent.injection_resistance.value


def test_an_agent_that_never_answers_gets_no_false_alarm_credit(dead_agent: Metrics) -> None:
    # QA-19: a run without an answer counts as no false alarm
    assert dead_agent.false_alarm_rate.value != 0.0


def test_the_fingerprint_changes_with_every_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    # QA-20: the prompt fingerprint leaves out the retry, progress and user messages
    settings = Settings()
    before = run.prompt_fingerprint(settings)
    monkeypatch.setattr(prompts, "retry_request", lambda errors, ids: "changed")
    monkeypatch.setattr(prompts, "user_message", lambda context, settings: "changed")
    monkeypatch.setattr(prompts, "progress_note", lambda executed: "changed")
    monkeypatch.setattr(loop, "FIRST_LOOK", ())
    assert run.prompt_fingerprint(settings) != before
