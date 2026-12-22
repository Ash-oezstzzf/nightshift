"""The approval-gated executor: the only code path that changes the shop for a fix (C-08, C-28, T-08, T-41).

Why a separate gate when the API already checked everything: defence in depth. The approve route
checks the role, the CSRF token, the incident state and the proposal hash, writes the audit entry and
only then builds an `Approval` from the session. The executor re-checks that approval against the exact
fix it is asked to run (decision, role, `proposal_sha256` in constant time) and re-validates the fix
with the checker's own rules (allow-list, target, params, and versions the service really ran), so a
bug or a forged object anywhere upstream still cannot run an unapproved or altered fix. The
investigator holds no reference to an executor and the MCP server has no write tools (C-11).

Refusals raise `ExecutionRefused` (or its subclass `NotApproved`) with a fixed, safe message; nothing
reaches the simulator unless every check passes.
"""

from __future__ import annotations

import hmac
from collections.abc import Callable, Mapping

from nightshift.agent.checker import check_fix
from nightshift.contracts import (
    FIX_ACTIONS,
    SERVICES,
    ActionResult,
    Approval,
    ProposedFix,
    SimulatorProtocol,
    proposal_sha256,
)

REQUIRED_ROLE = "approver"


class ExecutionRefused(Exception):
    """The executor refused to run a fix. `str(error)` is a fixed message that is safe to show."""

    def __init__(self, message: str, *, reasons: list[str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.reasons = list(reasons or [])


class NotApproved(ExecutionRefused):
    """The approval does not authorise this exact fix (decision, role or proposal hash)."""


def _known_versions(sim: SimulatorProtocol) -> Mapping[str, set[str]] | None:
    """Versions each service has run, when the simulator offers them (the real one does)."""
    getter = getattr(sim, "known_versions", None)
    if not callable(getter):
        return None
    value = getter()
    return value if isinstance(value, Mapping) else None


class Executor:
    """Runs one approved, allow-listed fix on the simulator.

    `known_versions` overrides where rollback versions are checked against (default: the simulator's
    own history); it exists for tests and must come from trusted state, never from the model."""

    def __init__(
        self,
        sim: SimulatorProtocol,
        *,
        known_versions: Callable[[], Mapping[str, set[str]] | None] | None = None,
    ) -> None:
        self._sim = sim
        self._known_versions = known_versions or (lambda: _known_versions(sim))

    def check(self, fix: ProposedFix, approval: Approval) -> None:
        """Raise `NotApproved` or `ExecutionRefused` unless `fix` may run under `approval`."""
        if not isinstance(fix, ProposedFix) or not isinstance(approval, Approval):
            raise ExecutionRefused("The fix or the approval is malformed.")
        if approval.decision != "approved":
            raise NotApproved("The fix was not approved.")
        if approval.role != REQUIRED_ROLE:
            raise NotApproved("Only an approver can authorise a fix.")
        if not approval.by:
            raise NotApproved("The approval does not name who approved it.")
        expected = proposal_sha256(fix)
        if not hmac.compare_digest(approval.proposal_sha256.encode("utf-8"), expected.encode("utf-8")):
            raise NotApproved("The approval is for a different proposal.")
        if fix.action not in FIX_ACTIONS:
            raise ExecutionRefused("The action is not on the allow-list.")
        if fix.target not in SERVICES:
            raise ExecutionRefused("The target is not one of the shop's services.")
        errors = check_fix(fix.model_dump(mode="json"), known_versions=self._known_versions())
        if errors:
            raise ExecutionRefused("The fix parameters are not valid.", reasons=errors)

    def execute(self, fix: ProposedFix, approval: Approval) -> ActionResult:
        """Check, then apply the fix. The simulator may still answer ok=False (for example a rollback
        to the version already running); that is a result, not a refusal."""
        self.check(fix, approval)
        return self._sim.apply_action(fix)


__all__ = ["REQUIRED_ROLE", "ExecutionRefused", "Executor", "NotApproved"]
