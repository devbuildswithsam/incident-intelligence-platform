"""The `jobs` and `job_steps` tables: work that runs in the background worker.

A job is something too slow for a web request: parsing a large log file,
running an AI investigation. The API creates the job (status "queued") and
answers at once; the worker process picks it up, runs its steps one by one
and records each step's progress, so the UI can show it live (ADR 0009).

    queued ──► running ──► succeeded
                  │
                  └──► failed ──(retry)──► queued   (continues at the failed step)

A step can also be "skipped": its job type decided, before running it, that
it isn't needed this time (OPS-62), and its message says why.

A step can stop the job to ask a person something (OPS-64, raise
`app.jobs.registry.Pause`): the step and the job become "waiting" and
`jobs.question` holds the question. Nothing runs while it waits, and it is
stored in Postgres, so a restart changes nothing. An answer (or the timeout's
default answer) queues the job again and the step runs once more, now with
the answer in its state:

    running ──► waiting ──(answer or timeout)──► queued ──► running ...
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    WAITING = "waiting"  # a step asked a person something (OPS-64)


class StepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"  # not needed this time; the message says why (OPS-62)
    WAITING = "waiting"  # waiting for a person's answer (OPS-64)


def _enum(enum_class: type[StrEnum], name: str) -> Enum:
    """VARCHAR + CHECK, like our other enums."""
    return Enum(
        enum_class,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=20,
        values_callable=lambda members: [member.value for member in members],
        validate_strings=True,
    )


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        # The worker's main query: "the oldest queued job".
        Index("ix_jobs_status_id", "status", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(50))  # "parse_log_file", "investigation", ...
    status: Mapped[JobStatus] = mapped_column(_enum(JobStatus, "status"), default=JobStatus.QUEUED)
    # The incident it belongs to, if any (to list an incident's jobs).
    incident_id: Mapped[int | None] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), index=True
    )
    # Input (what to work on) and the results the steps have produced so far.
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)  # times a worker started it
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Updated whenever the job makes progress. A running job with an old
    # heartbeat was interrupted (the worker stopped or crashed).
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # OPS-64: the open question while the job is "waiting": {"step", "question",
    # "options": [{"id", "label"}], "default", "asked_at", "deadline"}. None otherwise.
    question: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # OPS-85: who queued it (the signed-in user). The runner records the job's
    # audit events under this name. None for jobs queued with auth off.
    requested_by: Mapped[str | None] = mapped_column(String(100))
    # OPS-91: the API request that queued it; the worker logs with this ID.
    request_id: Mapped[str | None] = mapped_column(String(64))

    steps: Mapped[list["JobStep"]] = relationship(
        back_populates="job",
        order_by="JobStep.position",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    def __repr__(self) -> str:
        return f"<Job {self.id} {self.type} {self.status}>"


class JobStep(Base):
    __tablename__ = "job_steps"
    __table_args__ = (UniqueConstraint("job_id", "position"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)  # 1, 2, 3 ... the order they run in
    name: Mapped[str] = mapped_column(String(50))
    status: Mapped[StepStatus] = mapped_column(
        _enum(StepStatus, "step_status"), default=StepStatus.PENDING
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Progress or outcome in plain words ("Parsed 1,210 entries") or the error.
    message: Mapped[str | None] = mapped_column(Text)

    job: Mapped[Job] = relationship(back_populates="steps")

    def __repr__(self) -> str:
        return f"<JobStep {self.job_id}.{self.position} {self.name} {self.status}>"
