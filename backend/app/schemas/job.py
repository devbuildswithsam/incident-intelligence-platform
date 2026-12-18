"""Pydantic schemas for background jobs returned by the API (OPS-27)."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.job import JobStatus, StepStatus


class JobStepRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    position: int
    name: str
    status: StepStatus
    started_at: datetime | None
    finished_at: datetime | None
    message: str | None


class JobRead(BaseModel):
    """A job and its steps, for polling. The payload and results stay internal."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    type: str
    status: JobStatus
    incident_id: int | None
    error: str | None
    attempts: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    heartbeat_at: datetime | None
    request_id: str | None = None  # OPS-91: the request that queued it
    steps: list[JobStepRead]
