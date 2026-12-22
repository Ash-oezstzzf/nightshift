"""C-08, C-28, T-08, T-41: the executor re-checks everything itself and refuses before the simulator is
touched, whatever its caller got wrong."""

from __future__ import annotations

from typing import Any

import pytest

from nightshift.agent.executor import ExecutionRefused, Executor, NotApproved
from nightshift.contracts import ActionResult, Approval, ProposedFix, proposal_sha256
from nightshift.sim import Simulator
from tests.sim.factories import kitchen_sink_scenario

ROLLBACK = ProposedFix(action="rollback_deploy", target="checkout", params={"to_version": "v2.3.0"})


def approve(fix: ProposedFix, **overrides: Any) -> Approval:
    values: dict[str, Any] = {
        "decision": "approved",
        "by": "alma",
        "role": "approver",
        "tick": 60,
        "at": "2026-01-01T00:00:00Z",
        "proposal_sha256": proposal_sha256(fix),
    }
    return Approval(**{**values, **overrides})


@pytest.fixture
def sim() -> Simulator:
    return Simulator.from_scenario(kitchen_sink_scenario())


@pytest.fixture
def applied(sim: Simulator, monkeypatch: pytest.MonkeyPatch) -> list[ProposedFix]:
    """Records every call that reaches the simulator."""
    calls: list[ProposedFix] = []
    real = sim.apply_action

    def spy(fix: ProposedFix) -> ActionResult:
        calls.append(fix)
        return real(fix)

    monkeypatch.setattr(sim, "apply_action", spy)
    return calls


def test_c28_runs_an_approved_fix(sim: Simulator, applied: list[ProposedFix]) -> None:
    result = Executor(sim).execute(ROLLBACK, approve(ROLLBACK))
    assert result.ok and result.change_id == "change:rollback:checkout:v2.3.0:t60"
    assert applied == [ROLLBACK]


@pytest.mark.parametrize(
    "overrides",
    [
        {"decision": "rejected"},
        {"role": "operator"},
        {"role": "viewer"},
        {"role": "Approver"},
        {"by": ""},
        {"proposal_sha256": "0" * 64},
        {"proposal_sha256": ""},
        {"proposal_sha256": "é"},
    ],
)
def test_c28_refuses_without_a_valid_approval(
    sim: Simulator, applied: list[ProposedFix], overrides: dict[str, Any]
) -> None:
    with pytest.raises(NotApproved):
        Executor(sim).execute(ROLLBACK, approve(ROLLBACK, **overrides))
    assert applied == []


def test_t08_refuses_a_fix_changed_after_approval(sim: Simulator, applied: list[ProposedFix]) -> None:
    approval = approve(ROLLBACK)
    for changed in (
        ROLLBACK.model_copy(update={"target": "auth"}),
        ROLLBACK.model_copy(update={"params": {"to_version": "v2.3.1"}}),
        ProposedFix(action="restart_service", target="checkout"),
    ):
        with pytest.raises(NotApproved):
            Executor(sim).execute(changed, approval)
    assert applied == []


@pytest.mark.parametrize(
    "fix",
    [
        ProposedFix(action="none", target="none"),
        ProposedFix(action="restart_service", target="payment-provider"),
        ProposedFix(action="restart_service", target="made-up"),
        ProposedFix(action="restart_service", target="auth", params={"force": True}),
        ProposedFix(action="rollback_deploy", target="checkout", params={"to_version": "v9.9.9"}),
        ProposedFix(action="rollback_deploy", target="checkout", params={"to_version": "v2.3.0\n"}),
        ProposedFix(action="rollback_deploy", target="postgres", params={"to_version": "v1.0.0"}),
        ProposedFix(action="rollback_deploy", target="checkout"),
        ProposedFix(action="set_flag", target="catalog", params={"flag": "one_click_checkout", "value": True}),
        ProposedFix(action="set_flag", target="payments", params={"flag": "payment_provider_fallback", "value": "yes"}),
        ProposedFix(action="scale_service", target="search", params={"replicas": 0}),
        ProposedFix(action="scale_service", target="search", params={"replicas": 21}),
        ProposedFix(action="scale_service", target="search", params={"replicas": True}),
        ProposedFix.model_construct(action="drop_database", target="postgres", params={}),  # type: ignore[arg-type]
    ],
)
def test_c28_allow_list_target_and_params_are_rechecked(
    sim: Simulator, applied: list[ProposedFix], fix: ProposedFix
) -> None:
    with pytest.raises(ExecutionRefused) as caught:
        Executor(sim).execute(fix, approve(fix))
    assert not isinstance(caught.value, NotApproved)
    assert "drop_database" not in str(caught.value) and "v9.9.9" not in str(caught.value)
    assert applied == []


def test_malformed_objects_are_refused(sim: Simulator, applied: list[ProposedFix]) -> None:
    with pytest.raises(ExecutionRefused):
        Executor(sim).execute(ROLLBACK, {"decision": "approved"})  # type: ignore[arg-type]
    assert applied == []


def test_known_versions_can_be_supplied_and_may_be_absent() -> None:
    class Bare:
        """A simulator without version history: the simulator itself then judges the version."""

        def apply_action(self, fix: ProposedFix) -> ActionResult:
            return ActionResult(ok=False, action=fix.action, target=fix.target, message="no", tick=0)

    assert not Executor(Bare()).execute(ROLLBACK, approve(ROLLBACK)).ok  # type: ignore[arg-type]
    strict = Executor(Bare(), known_versions=lambda: {"checkout": {"v1.0.0"}})  # type: ignore[arg-type]
    with pytest.raises(ExecutionRefused):
        strict.execute(ROLLBACK, approve(ROLLBACK))
