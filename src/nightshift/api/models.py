"""Request and response models for the v1 API (C-12, T-05, T-09, T-11).

Every request body is pydantic strict mode with `extra="forbid"`: no type coercion, no unknown fields
(so nobody can smuggle `by` or `role` into an approval), bounded strings, enums for types and targets,
and ranges for numbers. Notes may not contain control characters other than tab and newlines. Path
IDs are matched against fixed patterns before anything looks them up.
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from nightshift.contracts import FaultType, IncidentStatus, ParamDef, Postmortem

INCIDENT_ID_PATTERN = r"^inc-[0-9a-f]{12}$"
SCENARIO_ID_PATTERN = r"^s[0-9]{2}-[a-z0-9-]{1,60}$"
ALERT_ID_PATTERN = r"^alert:[a-z][a-z0-9-]*:[a-z_]+:t[0-9]{1,5}$"
SHA256_PATTERN = r"^[0-9a-f]{64}$"
NOTE_PATTERN = r"^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f]*$"
NODE_PATTERN = r"^[a-z][a-z0-9-]{0,39}$"
PARAM_NAME_PATTERN = r"^[a-z_]{1,32}$"
MAX_NOTE = 500
MAX_SEED = 2**31 - 1
MAX_DELAY_TICKS = 120
MAX_ADVANCE_TICKS = 60

Note = Annotated[str, StringConstraints(min_length=1, max_length=MAX_NOTE, pattern=NOTE_PATTERN)]
ParamValue = float | bool | Annotated[str, StringConstraints(min_length=1, max_length=40)]


class _Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class ResetBody(_Strict):
    scenario_id: Annotated[str, StringConstraints(max_length=64, pattern=SCENARIO_ID_PATTERN)] | None = None
    seed: Annotated[int, Field(ge=0, le=MAX_SEED)] | None = None


class FaultBody(_Strict):
    type: FaultType
    target: Annotated[str, StringConstraints(max_length=40, pattern=NODE_PATTERN)]
    params: Annotated[
        dict[Annotated[str, StringConstraints(pattern=PARAM_NAME_PATTERN)], ParamValue], Field(max_length=4)
    ] = Field(default_factory=dict)
    delay_ticks: Annotated[int, Field(ge=0, le=MAX_DELAY_TICKS)] = 0


class AdvanceBody(_Strict):
    ticks: Annotated[int, Field(ge=1, le=MAX_ADVANCE_TICKS)]


class InvestigateBody(_Strict):
    alert_id: Annotated[str, StringConstraints(max_length=120, pattern=ALERT_ID_PATTERN)] | None = None
    note: Note | None = None


class DecisionBody(_Strict):
    """Approve or reject: only the hash of the proposal the person saw, and an optional note. Who
    decided always comes from the session."""

    proposal_sha256: Annotated[str, StringConstraints(min_length=64, max_length=64, pattern=SHA256_PATTERN)]
    note: Note | None = None


class Health(BaseModel):
    status: str = "ok"


class IncidentCreated(BaseModel):
    incident_id: str


class IncidentSummary(BaseModel):
    id: str
    status: IncidentStatus
    opened_tick: int
    opened_at: str
    title: str


class PostmortemOut(BaseModel):
    markdown: str
    postmortem: Postmortem


class FaultParamOut(ParamDef):
    options: list[str] | None = None  # for flag parameters: the flags that may be chosen


class FaultTypeOut(BaseModel):
    type: FaultType
    title: str
    category: str
    targets: list[str]
    params: list[FaultParamOut]


def fault_param(pdef: ParamDef, options: list[str] | None) -> FaultParamOut:
    data: dict[str, Any] = pdef.model_dump()
    return FaultParamOut(**data, options=options)


__all__ = [
    "ALERT_ID_PATTERN",
    "INCIDENT_ID_PATTERN",
    "SCENARIO_ID_PATTERN",
    "SHA256_PATTERN",
    "AdvanceBody",
    "DecisionBody",
    "FaultBody",
    "FaultParamOut",
    "FaultTypeOut",
    "Health",
    "IncidentCreated",
    "IncidentSummary",
    "InvestigateBody",
    "PostmortemOut",
    "ResetBody",
    "fault_param",
]
