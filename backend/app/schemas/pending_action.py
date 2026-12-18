"""Pydantic schemas for pending actions (OPS-31).

Each action type has its own payload shape, checked on create and on every
edit, so an approved action always has a payload its executor understands.
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.pending_action import ActionStatus, ActionType


class WorkNotePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=10_000)


class JiraDefectPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=3, max_length=255)
    description: str = Field(min_length=1, max_length=30_000)
    priority: str | None = Field(default=None, max_length=20)
    labels: list[str] = Field(default_factory=list, max_length=10)


class IncidentUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str | None = Field(default=None, max_length=50)
    priority: str | None = Field(default=None, max_length=20)
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def something_to_change(self) -> "IncidentUpdatePayload":
        if self.status is None and self.priority is None and self.note is None:
            raise ValueError("Give at least one of status, priority or note.")
        return self


class McpToolPayload(BaseModel):
    """A call to an external MCP write tool (OPS-72). The server must be in
    MCP_SERVERS and the tool in its write_tools (checked by ActionService)."""

    model_config = ConfigDict(extra="forbid")

    server: str = Field(min_length=1, max_length=50)
    tool: str = Field(min_length=1, max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)
    reason: str | None = Field(default=None, max_length=2000)


PAYLOADS: dict[ActionType, type[BaseModel]] = {
    ActionType.WORK_NOTE: WorkNotePayload,
    ActionType.JIRA_DEFECT: JiraDefectPayload,
    ActionType.INCIDENT_UPDATE: IncidentUpdatePayload,
    ActionType.MCP_TOOL: McpToolPayload,
}


class ActionCreate(BaseModel):
    """An engineer drafting an action by hand."""

    model_config = ConfigDict(extra="forbid")

    type: ActionType
    payload: dict[str, Any]


class ActionEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payload: dict[str, Any]


class ActionReject(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=2000)


class PendingActionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    incident_id: int
    investigation_id: int | None
    type: ActionType
    target_system: str
    payload: dict[str, Any]
    status: ActionStatus
    created_by: str
    created_at: datetime
    updated_at: datetime
    approved_by: str | None
    approved_at: datetime | None
    rejected_by: str | None
    rejected_at: datetime | None
    rejection_note: str | None
    executed_by: str | None
    executed_at: datetime | None
    executor: str | None
    result: dict[str, Any] | None
    error: str | None
