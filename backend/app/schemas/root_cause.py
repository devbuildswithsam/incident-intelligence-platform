"""Pydantic schemas for root causes (OPS-30)."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.root_cause import RootCauseSource, RootCauseStatus


class RootCauseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    incident_id: int
    investigation_id: int | None
    report_index: int | None
    title: str
    description: str
    confidence: str | None
    source: RootCauseSource
    status: RootCauseStatus
    evidence_ids: list[str]
    unsupported: bool
    status_note: str | None
    status_changed_by: str | None
    status_changed_at: datetime | None
    created_by: str
    created_at: datetime


class StatusChange(BaseModel):
    """An engineer's decision. Confirmed and Rejected need a note."""

    model_config = ConfigDict(extra="forbid")

    status: RootCauseStatus
    note: str | None = Field(default=None, max_length=2000)
